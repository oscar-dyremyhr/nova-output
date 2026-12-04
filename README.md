# Frontstage Data Platform

Infrastructure and data work for **Frontstage**: Azure resources, Entra ID groups and apps,
Databricks Unity Catalog with metric views as the semantic layer, and the jobs that load
and test the data. Everything runs in Frontstage's own Azure tenant and subscription.

Start with [HANDOVER.md](HANDOVER.md).

| Where | What |
|---|---|
| `platform.yaml` | Settings shared by every environment |
| `environments/<env>/` | What differs per environment (dev, tst, prd) and where its Terraform state lives |
| `ingestion.yaml`, `transforms/` | The tables you load, your dbt silver project (when used) |
| `infra/`, `bundle/` | Terraform stacks and the Databricks bundle |
| `.github/workflows/` | The pipeline: every change to the platform goes through it |

Change a setting, open a pull request, read the plan, merge: the pipeline deploys
dev → tst → prd (docs/CICD.md). Locally, for reading and testing:

```bash
make doctor                       # tools and versions (docs/TOOLS.md)
make preview ENV=dev           # check settings + show every name, no cloud access
make plan STACK=10-azure ENV=dev
```
