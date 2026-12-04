# frontstage: Frontstage AS

Frontstage AS runs live events and sells tickets (concerts, festivals, theatre, comedy) at ten
venues in Oslo, Bergen, Trondheim, Stavanger, Stockholm and Gothenburg. They want their data team
(engineers, analysts and data scientists) on one platform, and their business users to ask
Claude or Copilot about ticket sales, attendance and budget.

Frontstage is a fictional client and Nova's sandbox for live demos. It is onboarded exactly
like a paid one, with no mock sources: its own resource
group, workspace, catalog, Entra groups and Key Vault, English naming, the cheap profile with
cost controls on, and its source systems in a Postgres database that Nova connects to like
any client database.

## What they have

| System | Where | Tables | Into bronze as |
|---|---|---|---|
| Ticketing platform | Postgres, schema `ticketing` | venue, event, price_zone, customer, ticket_order, ticket, scan | `ticketing_*` |
| Finance budget | same server, schema `finance` | revenue_budget (venue x month) | `finance_revenue_budget` |

About 280 events (March 2025 to February 2027), 6 000 customers, 120 000 orders, 265 000
tickets and 235 000 gate scans, in NOK (Norway) and SEK (Sweden). Customer names and emails
stay in the source (`columns.exclude` in `ingestion.yaml`).

The data comes from `source_system/seed_frontstage.py` (fixed random seed, every name made up).
`source_system/compose.yaml` runs the database in Docker on this machine (127.0.0.1:5434). If
you host the Postgres image elsewhere, run the seed script against that server and change
`host`/`port` in `ingestion.yaml`.

## Environments

Three environments share `config.yaml`; `env/dev.yaml`, `env/tst.yaml` and `env/prd.yaml` hold
what differs (prd: ZRS storage, purge protection, longer retention, a larger budget). They share
one subscription for now. Every command takes `ENV=` ([docs/ENVIRONMENTS.md](../../docs/ENVIRONMENTS.md)).
Start with dev; tst and prd are the same commands with `ENV=tst` / `ENV=prd`. CI/CD: [docs/CICD.md](../../docs/CICD.md).

## Who gets access

| Group | Who | Access |
|---|---|---|
| `front-dev-admins` | Platform owners | Everything (owns the catalog) |
| `front-dev-users` | Business users asking Claude/Copilot/Genie | Metric views in `semantic` |
| `front-dev-engineers` | Data engineers | Read and write bronze, silver, gold; read ops; the ingestion secrets |
| `front-dev-analysts` | Analysts | Read gold + `semantic` |
| `front-dev-scientists` | Data scientists | Read silver, gold + `semantic` |

Defined in `config.yaml` under `entra.personas` (each group's `schemas:` lists its privileges).
Add people under `entra.group_members`.

## Config values (filled in 2026-11-25)

| # | Where in `config.yaml` | What |
|---|---|---|
| 1 | `azure.tenant_id` | Entra tenant id (Entra admin center > Overview) |
| 2 | `azure.subscription_id` | Subscription id (Azure portal > Subscriptions) |
| 3 | `client.owner_email`, `client.alert_emails` | Where budget and job failure emails go |
| 4 | `entra.group_members.admins` and `.users` | Your sign-in (gmail account: `you_gmail.com#EXT#@<tenant>.onmicrosoft.com`, or your object id) |
| 5 | `databricks.account_id` | accounts.azuredatabricks.net > user menu |
| 6 | (optional) `entra.group_members.engineers` / `.analysts` / `.scientists` | Test users, once created in Entra |

## Then

```bash
# 1. Their database (once): start it and fill it
mkdir -p ~/nova-data
printf 'NOVA_SECRET_FRONTSTAGE_POSTGRES_PASSWORD=%s\n' "$(openssl rand -hex 16)" > ~/nova-data/frontstage-postgres.env
docker compose -f clients/frontstage/source_system/compose.yaml --env-file ~/nova-data/frontstage-postgres.env up -d
set -a; . ~/nova-data/frontstage-postgres.env; set +a
~/.venvs/nova-ingest/bin/python clients/frontstage/source_system/seed_frontstage.py postgresql://frontstage@127.0.0.1:5434/frontstage

# 2. Check the config, then state storage in the subscription
make preview   CLIENT=frontstage ENV=dev
make bootstrap CLIENT=frontstage ENV=dev

# 3. Azure, Databricks, the bundle (asks y/N on each Terraform plan)
make up CLIENT=frontstage ENV=dev STEPS=10-run PYTHON=~/.venvs/nova-ingest/bin/python

# 4. Load their systems into bronze (on this machine, through the SQL warehouse) and check it
make ingest-local CLIENT=frontstage ENV=dev MODE=e2e PYTHON=~/.venvs/nova-ingest/bin/python

# 5. Draft silver from bronze, deploy and build it; then the Genie space
make scaffold CLIENT=frontstage ENV=dev PYTHON=~/.venvs/nova-ingest/bin/python
make up CLIENT=frontstage ENV=dev STEPS=bundle,silver,genie PYTHON=~/.venvs/nova-ingest/bin/python
```

Run steps 1 and 4 in the same terminal (step 4 reads the password from
`NOVA_SECRET_FRONTSTAGE_POSTGRES_PASSWORD`).

One checkout, several clients: every `make` target switches the stack's Terraform backend to the
client you name, and some targets (`bundle-run`, `genie-space`) read the outputs of whichever
client was used last. Don't run commands for two clients at the same time from the same folder.

Step 3 stops before `ingest`: the Databricks job cannot reach a database on this machine, so
step 4 loads it instead. A new tenant needs runbook step 8 between stack 10
and 20: `make up CLIENT=frontstage ENV=dev STEPS=10`, activate the Databricks account, fill in #5, then
`STEPS=20-run`.

A day of new sales, to show incremental loads:

```bash
~/.venvs/nova-ingest/bin/python clients/frontstage/source_system/seed_frontstage.py \
  postgresql://frontstage@127.0.0.1:5434/frontstage --new-orders 300
make ingest-local CLIENT=frontstage ENV=dev PYTHON=~/.venvs/nova-ingest/bin/python
```

## The subscription

Frontstage is the only client in the subscription (the earlier `oscar-sbx` sandbox was removed
2026-11-25). Everything Nova deploys is Frontstage's own (`rg-front-dev`, `dbw-front-dev`,
catalog `front_dev`, groups `front-dev-*`, its own state storage `rg-front-tfstate-dev`), and it carries the
subscription budget (2500) and cost anomaly alert, besides its resource group budget and
Databricks budget (USD 50). The workspace is assigned to the account's existing Sweden Central
Unity Catalog metastore (one per region per account).

Idle cost is close to zero (serverless warehouse auto-stops after 5 minutes, no NAT gateway,
no gateway until stack 30). See docs/COSTS.md.

## Names you will get (English template)

Microsoft CAF order, no product word (`naming.product` is empty):
`rg-front-dev`, `rg-front-tfstate-dev`, `dbw-front-dev`, `kv-front-dev-<rand>`, `stfrontdev<rand>`,
catalog `front_dev`, warehouse `wh-front-dev`, groups `front-dev-admins`,
`front-dev-users`, `front-dev-engineers`, `front-dev-analysts`, `front-dev-scientists`. Set `naming.product: <word>` in
`config.yaml` to put a product word after the type (`rg-<word>-front-dev`).
