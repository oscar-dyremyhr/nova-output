# CI/CD with GitHub Actions

Two workflows, no stored secrets:

| Workflow | When | What |
|---|---|---|
| `validate.yml` | every push and PR | `terraform fmt`, `validate`, config and naming checks on fixtures, Python/YAML checks, ingestion and silver demos. No cloud. |
| `infra.yml` (+ `_env.yml`) | PR, push to `main`, nightly, by hand | Per environment: config check and names, `terraform plan`, apply, bundle deploy and golden tests. |

`infra.yml` is off here until the repository variable `PLATFORM_CLIENT` names the client
folder. In a client's own repo (`make handover`) the client is filled in, so it runs as soon as
the GitHub environments exist. Environments come from `make envs`: `clients/<client>/env/*.yaml`
here, `environments/<env>/` in a client's repo ([ENVIRONMENTS.md](ENVIRONMENTS.md)).

In a client's repo the pipeline is the only way infrastructure changes: the handover has no
bootstrap (state is set up first, here) and expects `entra.github_deploy.infra_apply: true`.

## Flow

```
pull request   dev plan, tst plan                    (names + plan in the job summary; nothing applied)
push to main   dev:  plan -> apply -> bundle + tests
               tst:  plan -> apply -> bundle + tests  (only after dev succeeded)
               prd:  plan -> [approval] -> apply -> bundle + tests  (only after tst succeeded)
nightly        plan every environment; fails when something was changed by hand (drift)
by hand        Actions > infra > Run workflow: one environment, plan or plan + apply
```

prd is never planned from a pull request. The prd plan is made after tst has passed and is
shown in the run before a reviewer approves it; the apply job applies exactly that plan for
stack 10, then plans and applies stack 20 (and 30 with the gateway) in the same approved job.
One deploy per environment runs at a time (`concurrency`).

## Identities: one per environment, OIDC

Stack 10 creates `app-<client>-deploy-<env>` when `entra.github_deploy.repository` is set.
It trusts two GitHub environments only, never a bare branch or pull request:

| GitHub environment | Used by | Protection to set in GitHub (Settings > Environments) |
|---|---|---|
| `<code>-<env>-plan` | plan jobs | dev/tst: none. prd: deployment branches = `main` only. |
| `<code>-<env>` | apply + bundle | dev/tst: `main` only. prd: `main` only + required reviewers (+ wait timer if you like). |

Variables on each of these environments (not secrets):
`AZURE_CLIENT_ID` (output `github_deploy_client_id` of stack 10 for that environment),
`AZURE_TENANT_ID`, `AZURE_SUBSCRIPTION_ID`.

What the identity may do, by `entra.github_deploy.infra_apply`:

| | `false` (default) | `true` |
|---|---|---|
| Azure | Contributor on the environment's resource group; Storage Blob Data **Reader** on its state | Contributor + Role Based Access Control Administrator on the subscription; Storage Blob Data **Contributor** on its state |
| Entra (Microsoft Graph app roles) | none | Group.ReadWrite.All, Application.ReadWrite.OwnedBy, User.ReadBasic.All (admin consent given by whoever applies stack 10) |
| Databricks | workspace admin (bundle deploys) | + account admin (stack 20: groups, service principals) |
| Pipeline | bundle deploy + tests; an admin runs `make up` for infrastructure | plans and applies stacks 10/20/30, then the bundle |

Start with `false`: the first apply of each environment is always a person (`make up`), since
that apply creates the identity. Turn on `infra_apply` per environment (for example only in
`env/dev.yaml` first) when the client is ready to run infrastructure from Git. Every value in
the `true` column is marked **(verify)** in [VERIFY.md](VERIFY.md) until a client has run it.

## Setting it up

1. In `config.yaml`: `entra.github_deploy.repository: <owner>/<repo>` (and `infra_apply` per
   environment if wanted). `make up CLIENT=<c> ENV=<env> STEPS=10,20` for each environment.
2. GitHub > Settings > Environments: create `<code>-<env>` and `<code>-<env>-plan` for each
   environment with the protection above and the three variables.
3. GitHub > Settings > Variables: repository variable `PLATFORM_CLIENT = <client folder>` (not needed in a handover repo).
4. Open a PR: the dev and tst plans appear in the run summary. Merge: dev, tst, then prd after approval.

## Rules the pipeline keeps

- `YES=1` (apply without asking) is refused for prd outside CI.
- Plans are uploaded as short-lived artifacts (1 day) and applied by the same run only.
- Destroy is never automated: `make destroy` stays a person's action.
