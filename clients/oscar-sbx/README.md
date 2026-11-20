# oscar-sbx: Oscar's sandbox, set up exactly like a real client

This folder is the worked example. It uses the cheap sandbox profile (Sweden Central,
serverless only, budgets on, gateway in public demo mode), the English naming template,
and two test personas (CFO and store manager Bergen).

## Fill in these 5 things (everything else is already set)

| # | Where in `config.yaml` | What | Where to find it | When |
|---|---|---|---|---|
| 1 | `azure.tenant_id` | Your new Entra tenant id | Entra admin center > Overview | After creating the tenant (runbook step 1) |
| 2 | `azure.subscription_id` | Your subscription id | Azure portal > Subscriptions | Same |
| 3 | `client.owner_email`, `client.alert_emails` | Where budget and failure emails go | Any inbox you read | Now |
| 4 | `entra.group_members.admins` and `.users` | The email you signed up to Azure with (e.g. your gmail). Terraform finds it as the `…#EXT#@<tenant>.onmicrosoft.com` user. If that fails, use your object id: `az ad signed-in-user show --query id -o tsv` | Entra > Users | After step 1 |
| 5 | `databricks.account_id` | Databricks account id | accounts.azuredatabricks.net > user menu | Runbook step 8, before stack 20 |

Optional: create the test users `cfo@…` and `butikksjef@…` in Entra and uncomment them
under `entra.group_members`.

Ask → Automate is switched on here (`automate.enabled: true`, admins + CFO may write), so
you can try "save this and refresh weekly" once the gateway supports it. See
[docs/AUTOMATE.md](../../docs/AUTOMATE.md).

Want Norwegian names? Set `naming.template: nb`, then `make preview` to see them.

## Then

```bash
make preview   CLIENT=oscar-sbx                    # checks the config, shows every name
az login --tenant <tenant-id>
make bootstrap CLIENT=oscar-sbx                    # writes backend.hcl + state.tfvars.json here
make budget    CLIENT=oscar-sbx
make apply     CLIENT=oscar-sbx STACK=10-azure
#   ... runbook step 8: activate the Databricks account, fill in #5 ...
make apply     CLIENT=oscar-sbx STACK=20-databricks
make bundle-deploy CLIENT=oscar-sbx && make bundle-run CLIENT=oscar-sbx
make genie-space   CLIENT=oscar-sbx
```

Full steps: [docs/ONBOARDING.md](../../docs/ONBOARDING.md). `make preview` refuses to
continue while any `<placeholder>` is left in the required fields.

## Names you will get (English template)

`rg-nova-oscar-sbx`, `dbw-nova-oscar-sbx`, `kv-oscar-sbx-<rand>`, `stnovaoscarsbx<rand>`,
catalog `nova_oscar_sbx`, warehouse `wh-nova-oscar-sbx`, groups `nova-oscar-sbx-admins`,
`nova-oscar-sbx-users`, `nova-oscar-sbx-cfo`, `nova-oscar-sbx-butikksjef-bergen`.
