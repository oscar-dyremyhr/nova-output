# Naming

Every resource name comes from the client's naming convention. Nothing is hard-coded.
Pick a template in `config.yaml`, override any part, and run `make preview` to see
every name before anything is created.

```yaml
naming:
  template: en          # or nb, or your own file in config/naming/
  # any key below overrides the template
```

## Templates

| Template | File | Example | When |
|---|---|---|---|
| `en` (recommended) | `config/naming/en.yaml` | `rg-nova-acme-prd`, `dbw-nova-acme-prd`, `kv-acme-prd-ab12`, `nova-acme-prd-admins` | Default. Microsoft CAF abbreviations, recognised by every Azure admin and auditor; sorts by type in the portal. |
| `nb` | `config/naming/nb.yaml` | `nova-acme-prod-ressursgruppe`, `nova-acme-prod-databricks`, `acme-prod-hvelv-ab12`, `nova-acme-prod-administratorer` | Clients who want Norwegian names. Type last, so names read as Norwegian. |

To add a template (e.g. Swedish), copy `en.yaml` to `config/naming/sv.yaml` and set
`naming.template: sv`.

## How a name is built

```
name = parts in `pattern` order, joined by `separator`, empty parts skipped
parts: type     = abbreviations[<resource type>]     e.g. rg / ressursgruppe
       product  = product                             e.g. nova
       client   = client.code                         e.g. acme
       env      = environment_names[client.environment]  e.g. prd -> prod
       region   = region_codes[azure.location]        e.g. swedencentral -> sec
       purpose  = purposes[<qualifier>]               e.g. gateway / mcp
```

Then per resource type:
- storage accounts and container registries: lowercase letters and digits only (separator dropped),
- the Unity Catalog catalog: lowercase, `-` becomes `_`,
- container apps: lowercase,
- globally unique names (storage, key vault, registry) get a random 4-character suffix (`unique_suffix`).

Groups: `<product>-<client>-<env>-<role>`, where role is `roles.admins`, `roles.users` or
the persona's `name`.

## Settings

| Key | Meaning | Example |
|---|---|---|
| `pattern` | Order of parts for all names | `[type, product, client, env, purpose]` |
| `type_patterns` | Pattern for one resource type (for tight length limits) | `{ key_vault: [type, client, env] }` |
| `separator` | Between parts | `-` |
| `product` | Product word | `nova` |
| `environment_names` | Words for sbx/dev/prd | `{ sbx: sand, dev: utv, prd: prod }` |
| `region_codes` | Short region codes, used if `region` is in the pattern | `{ norwayeast: noe }` |
| `abbreviations` | Word per resource type | `{ resource_group: rg }` |
| `purposes` | Qualifier words | `{ gateway: mcp }` |
| `roles` | Group role words | `{ admins: administratorer }` |
| `overrides` | Exact name for one resource, bypasses everything | `{ storage_account: acmenovadata01 }` |
| `unique_suffix` | Random suffix on globally unique names | `true` |

Resource keys (for `overrides`, and `abbreviations` types) are listed by `make preview`
under `names`; the full list of type keys is at the top of `config/naming/en.yaml`.

## Rules that are checked

`make preview` (and every plan) fails with a list of offending names if any breaks these:

| Resource | Length | Characters |
|---|---|---|
| Resource group | 1-90 | letters, digits, `-_.()`, not ending in `.` |
| Storage account | 3-24 | lowercase letters, digits; globally unique |
| Key Vault | 3-24 | letters, digits, `-`; starts with a letter; globally unique |
| Container registry | 5-50 | lowercase letters, digits; globally unique |
| Container app | 2-32 | lowercase letters, digits, `-`; starts with a letter |
| Container Apps environment | 2-60 | lowercase letters, digits, `-` **(verify max)** |
| Log Analytics | 4-63 | letters, digits, `-` |
| Databricks workspace | 3-64 | letters, digits, `_-` |
| Budget | 1-63 | letters, digits, `_-` |
| Unity Catalog catalog | 1-255 | lowercase letters, digits, `_` |

Azure does not allow æ, ø, å in most names, so the Norwegian template writes ae, o, a.

## Best practice (what Nova recommends)

1. Use `en` unless the client has a strong reason; mixed-language estates get confusing fast.
2. Keep `client` and `env` in every name, so two clients or environments can never collide.
3. Keep `client.code` short (3-5 letters). Key Vault's 24-character limit is the usual problem.
4. Don't change naming after the first apply: a new name means Terraform replaces the resource (and for the workspace or storage, that loses data).
5. Use `overrides` for one-off names a client insists on, not a new template.
