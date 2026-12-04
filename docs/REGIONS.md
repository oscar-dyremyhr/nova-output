# Regions

Set with `azure.location` in `config.yaml`. Everything Nova deploys goes to that one region.

| | Sweden Central (`swedencentral`) | Norway East (`norwayeast`) |
|---|---|---|
| Data stays in | Sweden (EU) | Norway (EEA) |
| Databricks serverless SQL, jobs, pipelines | Yes | Yes |
| Databricks Apps | Yes | No |
| Model serving | Yes | No (per Microsoft's region table) |
| Genie / Genie One MCP processing location | **(verify: Designated Services geography)** | **(verify)** |
| Container Apps, Key Vault, ADLS | Yes | Yes |
| Recommended for | Sandbox, demos, clients fine with EU | Norwegian clients who require data in Norway |

Source: Azure Databricks feature region support
(https://learn.microsoft.com/azure/databricks/resources/feature-region-support).
Check it again before each client; the table changes.

Nova doesn't need Apps or model serving today, so Norway East works for the core
(metric views, warehouse, Genie). Run the sandbox once in each region and record what
differs here.
