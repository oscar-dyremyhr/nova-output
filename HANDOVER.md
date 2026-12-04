# Handover: Frontstage Data Platform

Prepared for Frontstage on 2026-12-04 (source revision 8e0631e).

## What is in this repo

| Where | What |
|---|---|
| `platform.yaml` | Your settings, shared by every environment. Ids and names only, no secrets. |
| `environments/<env>/` | Per environment: `platform.yaml` (only what differs: subscription, sizes, budget), `backend.hcl` and `state.tfvars.json` (where its Terraform state lives). |
| `ingestion.yaml`, `transforms/` | The tables you load and your dbt silver project, when used. |
| `config/` | Defaults for every setting, naming templates. |
| `infra/` | Terraform: Azure + Entra (stack 10), Databricks (20), gateway (30, optional). |
| `bundle/` | Databricks jobs: data loads, transforms, metric views, row filters, golden tests, Genie space config. |
| `.github/workflows/` | `infra.yml`: the pipeline. `validate.yml`: checks on every push. |
| `docs/` | Environments, CI/CD, what gets deployed, permissions, costs, naming, tools. |

## Environments

| Environment | Settings | Terraform state (storage account) | Pipeline |
|---|---|---|---|
| `dev` | `environments/dev/` | not set up yet | plan + apply |
| `tst` | `environments/tst/` | not set up yet | plan + apply |
| `prd` | `environments/prd/` | not set up yet | plan + apply |

State lives in your own subscription. Environments marked "not set up yet" get their state
storage from the team that set this platform up before they go live; nothing to bootstrap on your side.

## How changes are deployed

Everything goes through the pipeline (`.github/workflows/infra.yml`, docs/CICD.md):

1. Change `platform.yaml`, an environment's `platform.yaml`, the code or the bundle on a branch.
2. Open a pull request: settings are checked and every environment except prd is planned.
   The plans are in the run summary.
3. Merge to `main`: dev is planned and applied, then the bundle and golden tests run; then
   tst the same way; then prd, after a required reviewer approves.
4. Every night every environment is planned; the run fails if someone changed something by hand.

The pipeline signs in to Azure with GitHub OIDC: one deploy identity per environment, no stored
secrets. It trusts the repository in `entra.github_deploy.repository`
(`oscar-dyremyhr/frontstage`) and the GitHub environments below.

## Turn the pipeline on

Push this repo to that repository, then in GitHub > Settings > Environments create, per
environment, both environments with these three variables:

| GitHub environments | `AZURE_TENANT_ID` | `AZURE_SUBSCRIPTION_ID` | `AZURE_CLIENT_ID` |
|---|---|---|---|
| `front-dev` and `front-dev-plan` | `72876dc3-785b-44d7-82d9-c67341988dbb` | `a927e854-e824-42ca-b1ab-22378a494fc3` | `make output STACK=10-azure ENV=dev` → `github_deploy_client_id` |
| `front-tst` and `front-tst-plan` | `72876dc3-785b-44d7-82d9-c67341988dbb` | `a927e854-e824-42ca-b1ab-22378a494fc3` | `make output STACK=10-azure ENV=tst` → `github_deploy_client_id` |
| `front-prd` (required reviewers) and `front-prd-plan` | `72876dc3-785b-44d7-82d9-c67341988dbb` | `a927e854-e824-42ca-b1ab-22378a494fc3` | `make output STACK=10-azure ENV=prd` → `github_deploy_client_id` |

If you move the repository later, change `entra.github_deploy.repository` and have an admin
with Owner on the subscription run one `make apply STACK=10-azure ENV=<env>` per environment,
because the pipeline can't change the identity it runs as.

## First look on your machine

```bash
make doctor                      # tools (docs/TOOLS.md)
az login --tenant 72876dc3-785b-44d7-82d9-c67341988dbb
# nothing to compare yet: no environment is set up
```

## Taking full ownership

1. Give your own people the roles in docs/PERMISSIONS.md (subscription Owner, Databricks
   account and metastore admin, membership of the admins group).
2. Remove the delivery team's accounts: from `entra.group_members.admins` in `platform.yaml`
   (a pull request, like any change), from subscription roles, and as Databricks
   account/metastore admin.
3. Rotate the Copilot client secret if anyone outside your organisation saw it (Day 2 table in
   docs/ONBOARDING.md).

## Licence

The infrastructure code and everything generated for you (settings, metric views, tests,
Genie space config) is yours to keep and change, under the terms of your agreement.
