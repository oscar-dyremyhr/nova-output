# Handover: oscar-sbx

Prepared 2026-11-20 by Nova from nova-platform 1f22dbf.

## What is in this repo

| Folder | What |
|---|---|
| `clients/oscar-sbx/` | Your settings (`config.yaml`) and where Terraform keeps its state (`backend.hcl`, `state.tfvars.json`). Ids and names only, no secrets. |
| `config/` | Defaults for every setting, naming templates. |
| `infra/` | Terraform modules and stacks: Azure + Entra (10), Databricks (20), gateway (30, optional). |
| `bundle/` | Databricks jobs: data loads, transforms, metric views, row filters, golden tests, Genie space config. |
| `bootstrap/`, `scripts/` | One-time state setup, tool check, Genie space script. |
| `docs/` | Runbook, what gets deployed, permissions, costs, naming, tools. |
| `.github/workflows/` | Checks on every push; bundle deploy with GitHub OIDC (no stored secrets). |

## Where things live

- **Terraform state** is already in your subscription (storage account named in
  `clients/oscar-sbx/backend.hcl`). Nothing to migrate: anyone with access to that
  storage account and this repo can run `make plan`.
- **Secrets** are in your Key Vault, created by Terraform. None are in this repo.
- **Data, metric views and the Genie space** are in your Databricks workspace.

## Move it to your git host

```bash
cd oscar-sbx-nova-platform
git remote add origin <your repo URL>     # GitHub, Azure DevOps, GitLab …
git push -u origin main
```

Using GitHub Actions for deploys? Set `entra.github_deploy.repository` in
`clients/oscar-sbx/config.yaml` to your new `owner/repo`, run
`make apply STACK=10-azure` and `make apply STACK=20-databricks`, then follow
docs/ONBOARDING.md step 16 to add the environment variables in GitHub.

## First run on your machine

```bash
make doctor                      # tools (docs/TOOLS.md)
az login --tenant <tenant-id>
make plan STACK=10-azure         # expect: no changes
make plan STACK=20-databricks    # expect: no changes
```

A plan with no changes proves the repo, your access and the state match what runs today.

## Taking over from Nova (when you are ready)

1. Give your own people the roles in docs/PERMISSIONS.md (subscription Owner/Contributor,
   Databricks account and metastore admin, membership of the admins group).
2. Remove Nova's accounts: from the admins Entra group (`entra.group_members.admins`
   in config.yaml, then `make apply STACK=10-azure`), from subscription roles, and as
   Databricks account/metastore admin.
3. Rotate the Copilot client secret if Nova ever saw it (Day 2 table in docs/ONBOARDING.md).

## Licence

The infrastructure code and everything generated for you (config, metric views, tests,
Genie space config) is yours to keep and change, under the terms in your Nova
agreement.
