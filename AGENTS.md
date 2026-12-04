# AGENTS.md

Instructions for AI coding agents working in this repo.

- This repo deploys **Frontstage Data Platform** into frontstage's own Azure tenant.
- Every setting comes from `clients/frontstage/config.yaml` (merged over `config/defaults.yaml`), with `clients/frontstage/env/<env>.yaml` on top per environment (`ENV=<env>` on every make command). Don't hard-code names, SKUs or tiers in modules.
- Stacks run in order: `00-preview` → `10-azure` → `20-databricks` → `30-gateway` (optional).
- Never run `make apply` or `make destroy` without a person's explicit go-ahead. `make plan` first.
- No secrets in git. Secrets live in Key Vault.
- Terraform owns infrastructure (catalog, schemas, grants, warehouse); the bundle in `bundle/` owns jobs, transforms, metric views, row filters and golden tests. Golden tests must pass before a metric change ships.
- Grants are authoritative (`databricks_grants`): add people to Entra groups instead of granting by hand.
- `make fmt` and `make validate` before you finish a change; update `docs/WHAT_GETS_DEPLOYED.md` when you add or remove a resource.
