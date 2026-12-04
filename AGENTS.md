# AGENTS.md

Instructions for AI coding agents working in this repo.

- This repo runs **Frontstage Data Platform** for Frontstage in Frontstage's own Azure tenant.
- Every setting comes from `platform.yaml` (merged over `config/defaults.yaml`), then `environments/<env>/platform.yaml` for the environment. Pass `ENV=<env>` to every make command. Don't hard-code names, SKUs or tiers in modules.
- Stacks run in order: `00-preview` → `10-azure` → `20-databricks` → `30-gateway` (optional).
- Infrastructure changes are deployed by the pipeline (`.github/workflows/infra.yml`, docs/CICD.md): open a pull request, check the plan, merge. Never run `make apply`, `make up` or `make destroy` yourself without a person's explicit go-ahead.
- No secrets in git. Secrets live in Key Vault.
- Terraform owns infrastructure (catalog, schemas, grants, warehouse); the bundle in `bundle/` owns jobs, transforms, metric views, row filters and golden tests. Golden tests must pass before a metric change ships.
- Grants are authoritative (`databricks_grants`): add people to Entra groups instead of granting by hand.
- `make fmt` and `make validate` before you finish a change; update `docs/WHAT_GETS_DEPLOYED.md` when you add or remove a resource.
- The docs in `docs/` describe the generic kit: where they say `clients/<client>/config.yaml`, read `platform.yaml`; `clients/<client>/env/<env>.yaml` is `environments/<env>/platform.yaml`; `CLIENT=…` is not needed.
