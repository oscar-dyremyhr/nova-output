# Environments (dev, tst, prd)

One client, several environments, one shared config. Each environment is a full, separate
copy of the setup: its own resource group, Databricks workspace, catalog, groups, Key Vault,
Terraform state and deploy identity. Names differ only by the environment word
(`rg-front-dev`, `rg-front-tst`, `rg-front-prd`).

```
clients/<client>/
  config.yaml        shared by every environment: client code, tenant, naming, groups, ingestion, Genie
  env/dev.yaml       client.environment: dev + what differs (subscription, sizes, retention …)
  env/tst.yaml
  env/prd.yaml       production profile: ZRS storage, purge protection, longer retention …
  state/<env>/       backend.hcl + state.tfvars.json, written by make bootstrap ENV=<env> (not secret)
  ingestion.yaml     shared: the same sources and tables in every environment
  transforms/        shared: the silver dbt project, promoted dev -> tst -> prd with the code
```

A client without `env/` keeps working as before: one environment, set by `client.environment`
in `config.yaml`, state files next to it, no `ENV=`.

## In the client's own repo

`make handover` lays the same files out for one client, and the Makefile and workflows
detect it (a `platform.yaml` at the root):

| Here | Client's repo |
|---|---|
| `clients/<c>/config.yaml` | `platform.yaml` |
| `clients/<c>/env/<env>.yaml` | `environments/<env>/platform.yaml` |
| `clients/<c>/state/<env>/backend.hcl`, `state.tfvars.json` | `environments/<env>/backend.hcl`, `state.tfvars.json` |
| `clients/<c>/ingestion.yaml`, `transforms/` | `ingestion.yaml`, `transforms/` |
| `make plan CLIENT=<c> ENV=dev` | `make plan ENV=dev` |

A client without `env/` gets one folder, `environments/<client.environment>/`.

## How the files are merged

`config/defaults.yaml` < naming template < `config.yaml` < `env/<env>.yaml`.
The env file wins two levels deep: `storage.replication`, and also
`entra.github_deploy.infra_apply` without repeating the rest of `github_deploy`.
Lists and maps below that (personas, schemas, group members) are replaced as a whole.

Checked by `make preview` (and every plan):
- the env file sets `client.environment` to its own name (`env/prd.yaml` -> `prd`),
- it does not set `client.code`, `azure.tenant_id` or `naming` (one tenant per client;
  names change only through the environment word),
- everything else goes through the normal checks.

Subscriptions: one per environment is the Microsoft landing-zone default (set
`azure.subscription_id` in each env file). Sharing one also works, since every name carries
the environment. The Unity Catalog metastore is one per region and shared; each environment
has its own catalog in it.

## Commands

Every command takes `ENV=`. With an `env/` folder it is required (make stops and lists the
environments rather than guess).

```bash
make preview   CLIENT=frontstage ENV=dev
make bootstrap CLIENT=frontstage ENV=dev     # state storage rg-front-tfstate-dev
make budget    CLIENT=frontstage ENV=dev
make up        CLIENT=frontstage ENV=dev     # asks y/N per stack; YES=1 is refused for prd outside CI
make up        CLIENT=frontstage ENV=prd PLAN=1
```

`TARGET` (the bundle target) follows: `dev` = development mode (your own copy of the jobs,
schedules paused), `tst` and `prd` = production mode. Pass `TARGET=` to override.

Draft silver with `make scaffold ... ENV=dev` only: the dbt project is shared code, and tst/prd
get it through the pipeline.

## Adding or removing an environment

Add: copy `env/tst.yaml` to `env/<env>.yaml` (env is one of sbx, dev, tst, prd), set
`client.environment`, then `make bootstrap` and `make up` with `ENV=<env>`, and add the
GitHub environments ([CICD.md](CICD.md)).
Remove: `make destroy` per stack with that `ENV=`, then delete the file and `state/<env>/`.
