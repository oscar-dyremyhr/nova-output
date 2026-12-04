# Handover: Frontstage Data Platform

Prepared 2026-12-04 (source commit 6aa94fb).

## What is in this repo

| Folder | What |
|---|---|
| `clients/frontstage/` | Your settings (`config.yaml`, shared by every environment), what differs per environment (`env/<env>.yaml`: dev, tst, prd), the tables you load (`ingestion.yaml`, if any) and where Terraform keeps each environment's state (`state/<env>/backend.hcl`). Ids and names only, no secrets. |
| `config/` | Defaults for every setting, naming templates. |
| `infra/` | Terraform modules and stacks: Azure + Entra (10), Databricks (20), gateway (30, optional). |
| `bundle/` | Databricks jobs: data loads, transforms, metric views, row filters, golden tests, Genie space config. |
| `bootstrap/`, `scripts/` | One-time state setup, tool check, Genie space script. |
| `docs/` | Runbook, what gets deployed, permissions, costs, naming, tools. |
| `.github/workflows/` | Checks on every push; `infra.yml`: plan on PRs, dev -> tst -> prd on merge with approval before prd, nightly drift check, GitHub OIDC (no stored secrets). |

## Environments

- `dev`: `clients/frontstage/env/dev.yaml`
- `tst`: `clients/frontstage/env/tst.yaml`
- `prd`: `clients/frontstage/env/prd.yaml`

Every `make` command takes `ENV=<env>`, for example `make preview ENV=dev`.
Shared settings go in `config.yaml`; only what differs goes in `env/<env>.yaml`
(docs/ENVIRONMENTS.md).

## Where things live

- **Terraform state** lives in your own subscription, one storage account per environment. Where an environment has none yet, bootstrap creates it (nothing to migrate):
  - `dev`: not created yet. Run `make bootstrap ENV=dev` once; it writes `clients/frontstage/state/dev/backend.hcl`.
  - `tst`: not created yet. Run `make bootstrap ENV=tst` once; it writes `clients/frontstage/state/tst/backend.hcl`.
  - `prd`: not created yet. Run `make bootstrap ENV=prd` once; it writes `clients/frontstage/state/prd/backend.hcl`.
- **Secrets** are in your Key Vault, created by Terraform. None are in this repo.
- **Data, metric views and the Genie space** are in your Databricks workspace.

## Move it to your git host

```bash
cd frontstage-platform
git remote add origin <your repo URL>     # GitHub, Azure DevOps, GitLab …
git push -u origin main
```

CI/CD (docs/CICD.md): set `entra.github_deploy.repository` in
`clients/frontstage/config.yaml` to your new `owner/repo` and apply stacks 10 and 20
(`make up STEPS=10,20 ENV=<env>` for each environment). Then, in GitHub: the repository variable `NOVA_CLIENT=frontstage` (the
workflows read the client folder from it), and per environment the GitHub environments
`<code>-<env>` (prd: required reviewers) and `<code>-<env>-plan` with `AZURE_CLIENT_ID`,
`AZURE_TENANT_ID`, `AZURE_SUBSCRIPTION_ID`. Pull requests then show plans; merges deploy
dev -> tst -> prd.

## First run on your machine

```bash
make doctor                      # tools (docs/TOOLS.md)
az login --tenant <tenant-id>
make plan STACK=10-azure ENV=dev
make plan STACK=20-databricks ENV=dev
make plan STACK=10-azure ENV=tst
make plan STACK=20-databricks ENV=tst
make plan STACK=10-azure ENV=prd
make plan STACK=20-databricks ENV=prd
```

Environments that are not deployed yet show what will be created. Where something already runs, a plan with no changes proves the repo, your access and the state match it.

## Taking over from the team that set it up (when you are ready)

1. Give your own people the roles in docs/PERMISSIONS.md (subscription Owner/Contributor,
   Databricks account and metastore admin, membership of the admins group).
2. Remove the accounts of the team that set it up: from the admins Entra group (`entra.group_members.admins`
   in config.yaml, then `make apply STACK=10-azure ENV=<env>` for each environment), from subscription roles, and as
   Databricks account/metastore admin.
3. Rotate the Copilot client secret if anyone outside your organisation saw it (Day 2 table in docs/ONBOARDING.md).

## Licence

The infrastructure code and everything generated for you (config, metric views, tests,
Genie space config) is yours to keep and change, under the terms of your agreement.
