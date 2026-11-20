# What the client provides

Everything Nova deploys lives in the **client's own** Microsoft Entra tenant and Azure
subscription. This page is what the client (or Oscar, playing the client) must have,
decide and do. Send it to the client before the kickoff.

Items marked **(verify)** are assumptions to confirm on the first real onboarding.

## 1. Accounts and licences

| What | Why | Notes |
|---|---|---|
| **Microsoft Entra ID tenant** | Sign-in for people, groups that decide who sees which rows, app registrations | Any tenant works. A new one is created automatically when you sign up for Azure with a new email. |
| **Azure subscription** in that tenant, billed (Pay-As-You-Go or EA/MCA) | All resources, including Databricks, are billed here | Free trial subscriptions have low quotas and a spending cap; fine for a first look, but switch to Pay-As-You-Go before real use. Serverless Databricks does not use the subscription's VM quota. |
| **Azure Databricks account** | Created automatically with the first workspace | Activated when a Global Administrator signs in to https://accounts.azuredatabricks.net once. |
| **Claude** (Pro, Max, Team or Enterprise) | Path A/B custom connector | Team/Enterprise: an owner may need to allow custom connectors. **(verify current plan rules)** |
| **ChatGPT** (optional) | Path A Genie plugin or Path B app | Business/Enterprise for the Databricks Genie plugin; Plus/Pro via Developer Mode. |
| **Microsoft 365 with Teams + Copilot Studio** (optional) | Copilot/Teams front door (Path B) | A fresh Azure tenant has no Microsoft 365. Add a Microsoft 365 Business trial and a Copilot Studio trial to the same tenant. **(verify trial availability in Norway)** |
| **GitHub repo access** (optional) | CI deploys with OIDC, no stored secrets | Only if the client wants CI; otherwise deploys run from a laptop. |

## 2. People and roles

One person can hold all of these in a sandbox. In production, split them.

| Role | Where | Needed for | Can be removed after onboarding? |
|---|---|---|---|
| **Owner** on the subscription | Azure | Bootstrap and stack 10 (creates resources and role assignments) | Yes; keep Contributor for day-2 changes |
| **Global Administrator** (or Application Administrator + Groups Administrator + Cloud Application Administrator) | Entra ID | Stack 10: app registrations, groups, admin consent | Yes |
| **Databricks account admin** | accounts.azuredatabricks.net | Stack 20: account groups, service principals, OAuth apps, budgets | Yes |
| **Databricks workspace admin** | the workspace | Stack 20 + bundle: Unity Catalog, warehouse, grants | Keep for Nova's operator |
| **Metastore admin** (or the privileges CREATE CATALOG, CREATE EXTERNAL LOCATION, CREATE STORAGE CREDENTIAL) | Unity Catalog | Stack 20, and `automate.audit.system_tables` (MANAGE on system schemas) | Yes. **(verify whether workspace admins get these on auto-provisioned metastores)** |
| **Teams admin / Power Platform admin** (optional) | Microsoft 365 | Publishing the Copilot Studio agent to Teams | — |

See [PERMISSIONS.md](PERMISSIONS.md) for exactly what each identity gets. Tools for whoever runs the deploy: [TOOLS.md](TOOLS.md).

## 3. Information to send Nova

All of this goes into `clients/<client>/config.yaml`. None of it is secret.

| Setting | Where to find it |
|---|---|
| `azure.tenant_id` | Entra admin center > Overview > Tenant ID |
| `azure.subscription_id` | Azure portal > Subscriptions |
| `azure.location` | Your choice: `swedencentral` (all features) or `norwayeast` (data stays in Norway, fewer features). See [REGIONS.md](REGIONS.md). |
| `client.code` | Short code you choose, 2-8 lowercase letters/digits, e.g. `acme` |
| `client.owner_email`, `client.alert_emails` | Who gets budget and failure emails |
| `naming.template` | `en` (Microsoft CAF abbreviations) or `nb` (Norwegian words), or your own. See [NAMING.md](NAMING.md). |
| `cost.budget_amount`, `cost.subscription_budget` | Monthly alert levels in the billing currency |
| `entra.personas` | Groups whose rows differ (e.g. CFO, store managers per region) |
| `entra.group_members` | Initial people per group (they must exist in the tenant). Sign-in name, guest email, or object id |
| `databricks.account_id` | After the workspace exists: account console > user menu > Account ID |

## 4. Decisions to make

| Decision | Options | Nova's default |
|---|---|---|
| Region | Sweden Central / Norway East | Sweden Central for sandbox; test Norway East for Norwegian production |
| How people ask | Path A (Genie One MCP, users sign in to Databricks) / Path B (Nova gateway, Entra sign-in) / both | Path A; Path B for Teams/Copilot or public demo |
| Who sees what | Personas and their row rules | CFO sees all; managers see their unit |
| Network | Public endpoints (sandbox) / private link + VNet injection (production) | Public in sandbox. Private networking is not in the scaffold yet. |
| Naming | `en`, `nb`, or custom | `en` |
| Budgets | Amounts and recipients | 1,500 / month for Nova's resource group, 2,500 for the subscription |
| Ask → Automate add-on | Off / on, and which groups may write | Off; admins only when on |
| Data residency sign-off | Where Genie and the LLM calls process data | Document per client; **(verify Designated Services geography for Norway East)** |

## 5. Things only the client can do

1. Create the tenant and subscription, and add a payment method.
2. Create (or invite) the user accounts that will use Nova.
3. Sign in once to https://accounts.azuredatabricks.net as Global Administrator to activate the Databricks account.
4. Approve admin consent for the Nova apps (Terraform does it if the runner is Global Admin).
5. Add the connector in Claude / ChatGPT, and (optional) publish the Copilot Studio agent to Teams.
6. Confirm the answers to the golden questions (finance signs off the numbers).
