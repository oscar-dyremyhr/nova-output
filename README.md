# frontstage: Nova data platform

Infrastructure and data work for **frontstage**'s Nova setup: Azure resources, Entra ID
groups and apps, Databricks Unity Catalog with metric views as the semantic layer,
and the jobs that load and test the data. Everything runs in frontstage's own Azure
tenant and subscription.

Start with [HANDOVER.md](HANDOVER.md). Day-to-day steps are in
[docs/ONBOARDING.md](docs/ONBOARDING.md) (section "Day 2" and "Troubleshooting").

```bash
make doctor          # tools and versions (docs/TOOLS.md)
make preview         # check config + show every name, no cloud access
make plan STACK=10-azure
make bundle-deploy && make bundle-run
```

Settings: `clients/frontstage/config.yaml` (defaults in `config/defaults.yaml`).
