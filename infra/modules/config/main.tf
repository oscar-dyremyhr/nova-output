# Reads the client's config.yaml, fills gaps from config/defaults.yaml and the
# chosen naming template, and checks every setting against its allowed values.
# All stacks call this module, so a client has exactly one config file.

locals {
  repo_root = "${path.module}/../../.."
  defaults  = yamldecode(file("${local.repo_root}/config/defaults.yaml"))
  # No try(): a broken YAML file must stop here with the parser's line number,
  # not fall back to defaults and report confusing "required" errors.
  base_client = yamldecode(file(var.config_file))

  # Optional environment overlay (clients/<client>/env/<env>.yaml): wins over config.yaml
  # two levels deep (section.key, and section.key.subkey for maps such as entra.github_deploy).
  # try() instead of conditionals: YAML sections have different object types.
  env_client = yamldecode(var.env_file == "" ? "{}" : file(var.env_file))
  # clients/<c>/env/<env>.yaml, or in a client's own repo environments/<env>/platform.yaml.
  env_name = var.env_file == "" ? "" : (basename(var.env_file) == "platform.yaml" ? basename(dirname(var.env_file)) : trimsuffix(basename(var.env_file), ".yaml"))
  client = {
    for s in distinct(concat(keys(local.base_client), keys(local.env_client))) : s => try(
      merge(local.base_client[s], { for k, v in local.env_client[s] : k => try(merge(local.base_client[s][k], v), v) }),
      local.env_client[s],
      local.base_client[s]
    )
  }

  # One level deep: client.section.key wins over defaults.section.key.
  # Maps inside a section (personas, schemas, oauth clients …) are replaced as a whole.
  merged = {
    for section, dflt in local.defaults : section => merge(dflt, try(local.client[section], {}))
  }

  # automate has sub-sections that are merged one more level.
  automate = merge(local.merged.automate, {
    for sub in ["actions", "tests", "audit"] :
    sub => merge(local.defaults.automate[sub], try(local.client.automate[sub], {}))
  })

  # entra has sub-sections that are merged one more level.
  entra = merge(local.merged.entra, {
    for sub in ["gateway_api", "copilot_client", "github_deploy"] :
    sub => merge(local.defaults.entra[sub], try(local.client.entra[sub], {}))
  })

  # Naming: template file, then the client's own naming keys on top (maps merged).
  naming_template_name = try(local.client.naming.template, local.defaults.naming.template)
  naming_template      = yamldecode(file("${local.repo_root}/config/naming/${local.naming_template_name}.yaml"))
  client_naming        = { for k, v in try(local.client.naming, {}) : k => v if k != "template" }
  naming = merge(local.naming_template, local.client_naming, {
    for k in ["environment_names", "type_patterns", "abbreviations", "purposes", "roles", "overrides"] :
    k => merge(try(local.naming_template[k], {}), try(local.client_naming[k], {}))
  }, { product = local.naming_product })

  # naming.product: the client's value if the key is there (even blank), else the template's.
  # `product:` left blank in YAML is null; null and "" both mean "no product".
  naming_product_raw = contains(keys(local.client_naming), "product") ? local.client_naming.product : try(local.naming_template.product, null)
  naming_product     = local.naming_product_raw == null ? "" : tostring(local.naming_product_raw)

  config = merge(local.merged, { entra = local.entra, automate = local.automate, naming = local.naming })
  c      = local.config

  # Schema privileges a role group may get (entra.personas.<key>.schemas). No ALL PRIVILEGES / MANAGE:
  # ownership stays with admins.
  schema_privileges = ["USE SCHEMA", "SELECT", "MODIFY", "EXECUTE", "REFRESH", "READ VOLUME", "WRITE VOLUME", "CREATE TABLE", "CREATE FUNCTION", "CREATE MATERIALIZED VIEW", "CREATE VOLUME", "APPLY TAG"]

  guid = "^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$"

  # [condition, message]. Every enumerated setting in defaults.yaml has a check here.
  checks = [
    [can(regex("^[a-z][a-z0-9]{1,7}$", local.c.client.code)), "client.code must be 2-8 lowercase letters/digits starting with a letter"],
    [contains(["sbx", "dev", "tst", "prd"], local.c.client.environment), "client.environment: sbx | dev | tst | prd"],
    [local.env_name == "" || try(local.env_client.client.environment, "") == local.env_name, "the environment file must set client.environment to <env> (its file or folder name)"],
    [try(local.env_client.client.code, null) == null, "env/<env>.yaml must not set client.code: it is shared by every environment (set it in config.yaml)"],
    [try(local.env_client.azure.tenant_id, null) == null, "env/<env>.yaml must not set azure.tenant_id: one tenant per client (set it in config.yaml)"],
    [try(local.env_client.naming, null) == null, "env/<env>.yaml must not set naming: names differ by environment only through client.environment"],
    [can(regex("^([a-z][a-z0-9]{1,9})?$", local.c.naming.product)), "naming.product: empty (left out of names) or 2-10 lowercase letters/digits starting with a letter"],
    [can(regex("@", local.c.client.owner_email)), "client.owner_email is required"],
    [length(local.c.client.alert_emails) > 0, "client.alert_emails needs at least one address"],
    [alltrue([for k in ["client_name", "product_name", "prepared_by"] : can(regex("^[^\"`$\\\\]{0,60}$", try(local.c.handover[k], "")))]), "handover.client_name, product_name, prepared_by: plain text, at most 60 characters, no quotes, backticks, $ or backslashes"],
    [try(local.env_client.handover, null) == null, "env/<env>.yaml must not set handover: it is shared by every environment (set it in config.yaml)"],
    [alltrue([for s in concat([local.c.client.owner_email, local.c.client.code], local.c.client.alert_emails, flatten(values(local.c.entra.group_members))) : !strcontains(s, "<")]), "replace the <placeholders> in client.* and entra.group_members"],
    [can(regex(local.guid, local.c.azure.tenant_id)), "azure.tenant_id must be a GUID"],
    [can(regex(local.guid, local.c.azure.subscription_id)), "azure.subscription_id must be a GUID"],
    [contains(["databricks", "fabric", "snowflake"], local.c.platform.type), "platform.type: databricks | fabric | snowflake"],
    [fileexists("${local.repo_root}/config/naming/${local.naming_template_name}.yaml"), "naming.template: no such file config/naming/<template>.yaml"],
    [contains(["Standard_LRS", "Standard_ZRS", "Standard_GRS", "Standard_RAGRS"], local.c.state.storage_sku), "state.storage_sku: Standard_LRS | Standard_ZRS | Standard_GRS | Standard_RAGRS"],
    [contains(["PerGB2018", "CapacityReservation"], local.c.log_analytics.sku), "log_analytics.sku: PerGB2018 | CapacityReservation"],
    [local.c.log_analytics.retention_days >= 30 && local.c.log_analytics.retention_days <= 730, "log_analytics.retention_days: 30-730"],
    [contains(["web", "other"], local.c.application_insights.application_type), "application_insights.application_type: web | other"],
    [contains([30, 60, 90, 120, 180, 270, 365, 550, 730], local.c.application_insights.retention_days), "application_insights.retention_days: 30|60|90|120|180|270|365|550|730"],
    [local.c.application_insights.sampling_percentage >= 0 && local.c.application_insights.sampling_percentage <= 100, "application_insights.sampling_percentage: 0-100"],
    [contains(["standard", "premium"], local.c.key_vault.sku), "key_vault.sku: standard | premium"],
    [local.c.key_vault.soft_delete_retention_days >= 7 && local.c.key_vault.soft_delete_retention_days <= 90, "key_vault.soft_delete_retention_days: 7-90"],
    [contains(["Standard", "Premium"], local.c.storage.account_tier), "storage.account_tier: Standard | Premium"],
    [contains(["LRS", "ZRS", "GRS", "RAGRS", "GZRS", "RAGZRS"], local.c.storage.replication), "storage.replication: LRS | ZRS | GRS | RAGRS | GZRS | RAGZRS"],
    [contains(["Hot", "Cool", "Cold"], local.c.storage.access_tier), "storage.access_tier: Hot | Cool | Cold"],
    [local.c.storage.min_tls_version == "TLS1_2", "storage.min_tls_version: TLS1_2"],
    [contains(local.c.storage.containers, local.c.storage.managed_storage_container), "storage.managed_storage_container must be one of storage.containers"],
    [alltrue([for n in local.c.storage.containers : length(n) >= 3 && length(n) <= 63 && can(regex("^[a-z0-9]+(-[a-z0-9]+)*$", n))]), "storage.containers: each name 3-63 chars, lowercase letters, digits and single hyphens (e.g. landing, catalog)"],
    [local.c.storage.blob_soft_delete_days >= 1 && local.c.storage.blob_soft_delete_days <= 365, "storage.blob_soft_delete_days: 1-365"],
    [local.c.storage.container_soft_delete_days >= 1 && local.c.storage.container_soft_delete_days <= 365, "storage.container_soft_delete_days: 1-365"],
    [contains(["standard", "premium", "trial"], local.c.databricks_workspace.sku), "databricks_workspace.sku: standard | premium | trial"],
    [local.c.databricks_workspace.sku != "standard", "databricks_workspace.sku: Unity Catalog, SQL warehouses and Genie need premium (or trial)"],
    [contains([1, 2], local.c.entra.gateway_api.access_token_version), "entra.gateway_api.access_token_version: 1 | 2"],
    [local.c.entra.copilot_client.secret_rotation_months >= 1 && local.c.entra.copilot_client.secret_rotation_months <= 24, "entra.copilot_client.secret_rotation_months: 1-24"],
    [alltrue([for x in [local.c.entra.github_deploy.infra_apply] : contains([true, false], x)]), "entra.github_deploy.infra_apply: true | false"],
    [local.c.entra.github_deploy.repository == "" || can(regex("^[\\w.-]+/[\\w.-]+$", local.c.entra.github_deploy.repository)), "entra.github_deploy.repository: owner/repo or empty"],
    [alltrue([for k in keys(local.c.entra.group_members) : contains(concat(["admins", "users"], keys(local.c.entra.personas)), k)]), "entra.group_members keys must be admins, users or a persona key"],
    [alltrue([for k in keys(local.c.entra.personas) : !contains(["admins", "users"], k)]), "entra.personas: admins and users are reserved keys"],
    [alltrue([for k, p in local.c.entra.personas : can(regex("^[a-z0-9][a-z0-9-]{0,29}$", p.name))]), "entra.personas.<key>.name: 1-30 lowercase letters, digits, - (the group word)"],
    [alltrue(flatten([for k, p in local.c.entra.personas : [for s in keys(try(p.schemas, {})) : contains(keys(local.c.unity_catalog.schemas), s) && s != local.c.unity_catalog.semantic_schema]])), "entra.personas.<key>.schemas: keys must be schemas in unity_catalog.schemas, not the semantic schema (every group reads that already)"],
    [alltrue(flatten([for k, p in local.c.entra.personas : [for privs in values(try(p.schemas, {})) : [for x in privs : contains(local.schema_privileges, x)]]])), "entra.personas.<key>.schemas: privileges must be from ${join(", ", local.schema_privileges)}"],
    [contains(["Monthly", "Quarterly", "Annually"], local.c.cost.time_grain), "cost.time_grain: Monthly | Quarterly | Annually"],
    [local.c.cost.budget_amount > 0, "cost.budget_amount must be > 0"],
    [alltrue([for t in local.c.cost.actual_thresholds : t > 0 && t <= 1000]), "cost.actual_thresholds: percentages 1-1000"],
    [contains([true, false], local.c.databricks.add_deployer_to_admins), "databricks.add_deployer_to_admins: true | false"],
    [contains(["azure-cli", "github-oidc-azure", "azure-msi", "azure-client-secret"], local.c.databricks.auth_type), "databricks.auth_type: azure-cli | github-oidc-azure | azure-msi | azure-client-secret"],
    [contains(["OPEN", "ISOLATED"], local.c.unity_catalog.isolation_mode), "unity_catalog.isolation_mode: OPEN | ISOLATED"],
    [contains(keys(local.c.unity_catalog.schemas), local.c.unity_catalog.semantic_schema), "unity_catalog.semantic_schema must be one of unity_catalog.schemas"],
    [contains(["2X-Small", "X-Small", "Small", "Medium", "Large", "X-Large", "2X-Large", "3X-Large", "4X-Large"], local.c.warehouse.size), "warehouse.size: 2X-Small | X-Small | Small | Medium | Large | X-Large | 2X-Large | 3X-Large | 4X-Large"],
    [local.c.warehouse.min_clusters >= 1 && local.c.warehouse.max_clusters >= local.c.warehouse.min_clusters && local.c.warehouse.max_clusters <= 30, "warehouse: 1 <= min_clusters <= max_clusters <= 30"],
    [local.c.warehouse.auto_stop_mins >= 1, "warehouse.auto_stop_mins must be >= 1"],
    [contains(["PRO", "CLASSIC"], local.c.warehouse.type), "warehouse.type: PRO | CLASSIC"],
    [!local.c.warehouse.serverless || local.c.warehouse.type == "PRO", "warehouse: serverless needs type PRO"],
    [contains(["CHANNEL_NAME_CURRENT", "CHANNEL_NAME_PREVIEW"], local.c.warehouse.channel), "warehouse.channel: CHANNEL_NAME_CURRENT | CHANNEL_NAME_PREVIEW"],
    [local.c.oauth.access_token_ttl_minutes >= 5 && local.c.oauth.access_token_ttl_minutes <= 1440, "oauth.access_token_ttl_minutes: 5-1440"],
    [local.c.oauth.refresh_token_ttl_minutes >= 5 && local.c.oauth.refresh_token_ttl_minutes <= 129600, "oauth.refresh_token_ttl_minutes: 5-129600"],
    [contains(["SPOT_WITH_FALLBACK_AZURE", "ON_DEMAND_AZURE", "SPOT_AZURE"], local.c.databricks_cost.availability), "databricks_cost.availability: SPOT_WITH_FALLBACK_AZURE | ON_DEMAND_AZURE | SPOT_AZURE"],
    [local.c.databricks_cost.auto_termination_minutes >= 10 && local.c.databricks_cost.auto_termination_minutes <= 10000, "databricks_cost.auto_termination_minutes: 10-10000"],
    [length(local.c.databricks_cost.node_types) > 0, "databricks_cost.node_types needs at least one VM size"],
    [!local.c.automate.enabled || local.c.platform.type == "databricks", "automate.enabled needs platform.type = databricks"],
    [contains(["user", "service_principal"], local.c.automate.run_as), "automate.run_as: user | service_principal"],
    [!local.c.automate.enabled || local.c.gateway_identity.enabled, "automate.enabled needs gateway_identity.enabled (the gateway performs the actions)"],
    [contains(["email", "teams", "none"], local.c.automate.notify), "automate.notify: email | teams | none"],
    [alltrue([for g in concat(local.c.automate.allowed_groups, local.c.automate.reader_groups) : contains(concat(["admins", "users"], keys(local.c.entra.personas)), g)]), "automate.allowed_groups / reader_groups: admins, users or a persona key"],
    [alltrue([for s in local.c.automate.source_schemas : contains(keys(local.c.unity_catalog.schemas), s)]), "automate.source_schemas must be schemas in unity_catalog.schemas"],
    [alltrue([for a in local.c.automate.confirm_actions : contains(keys(local.c.automate.actions), a)]), "automate.confirm_actions: names from automate.actions"],
    [!local.c.automate.actions.create_pipeline || local.c.automate.pipeline_repository != "", "automate.actions.create_pipeline needs automate.pipeline_repository"],
    [local.c.automate.tests.fail_closed, "automate.tests.fail_closed must stay true (unchecked data is never published)"],
    [!local.c.ingestion.enabled || local.c.platform.type == "databricks", "ingestion.enabled needs platform.type = databricks"],
    [can(regex("^[A-Za-z0-9_.@-]{0,128}$", local.c.ingestion.secret_scope)), "ingestion.secret_scope: up to 128 letters, digits, _ - . @ (empty = from naming)"],
    [can(regex("^[A-Za-z0-9_.-]+\\.ya?ml$", local.c.ingestion.tables_file)), "ingestion.tables_file: a .yaml file name in clients/<client>/"],
    [contains([true, false], local.c.ingestion.key_vault_backed), "ingestion.key_vault_backed: true | false"],
    [!local.c.ingestion.enabled || contains(keys(local.c.unity_catalog.schemas), local.c.ingestion.landing_schema), "ingestion.landing_schema must be a schema in unity_catalog.schemas"],
    [!local.c.ingestion.enabled || contains(local.c.storage.containers, "landing"), "ingestion.enabled needs a \"landing\" container in storage.containers (the landing zone)"],
    [can(regex("^[a-z0-9_]{1,255}$", local.c.ingestion.landing_volume)), "ingestion.landing_volume: lowercase letters, digits and _"],
    [can(regex("^[A-Za-z0-9_-]+(/[A-Za-z0-9_-]+)*$", local.c.ingestion.landing_folder)), "ingestion.landing_folder: a folder path like dlt or raw/dlt"],
    [can(regex("^[A-Za-z0-9_-]+$", local.c.silver.transforms_dir)), "silver.transforms_dir: one folder name in clients/<client>/, like transforms"],
    [contains(keys(local.c.unity_catalog.schemas), local.c.silver.schema), "silver.schema must be a schema in unity_catalog.schemas"],
    [alltrue([for g in local.c.ingestion.reader_groups : contains(concat(["admins", "users"], keys(local.c.entra.personas)), g)]), "ingestion.reader_groups: admins, users or a persona key"],
    [contains(["public", "oauth"], local.c.gateway.mode), "gateway.mode: public | oauth"],
    [contains([0.25, 0.5, 0.75, 1, 1.25, 1.5, 1.75, 2], local.c.gateway.cpu), "gateway.cpu: 0.25 | 0.5 | 0.75 | 1 | 1.25 | 1.5 | 1.75 | 2"],
    [local.c.gateway.memory == "${local.c.gateway.cpu * 2}Gi", "gateway.memory must be 2 x cpu in Gi, e.g. cpu 0.5 -> 1Gi"],
    [local.c.gateway.min_replicas >= 0 && local.c.gateway.max_replicas >= max(1, local.c.gateway.min_replicas) && local.c.gateway.max_replicas <= 300, "gateway: 0 <= min_replicas <= max_replicas <= 300"],
    [contains(["Single", "Multiple"], local.c.gateway.revision_mode), "gateway.revision_mode: Single | Multiple"],
    [contains(["auto", "http", "http2"], local.c.gateway.transport), "gateway.transport: auto | http | http2"],
    [contains(["Basic", "Standard", "Premium"], local.c.gateway.registry_sku), "gateway.registry_sku: Basic | Standard | Premium"],
  ]

  errors = [for chk in local.checks : chk[1] if !chk[0]]
}
