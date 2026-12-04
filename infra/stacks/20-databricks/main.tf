# Stack 20-databricks: identities in the Databricks account, then Unity Catalog,
# warehouse and grants in the client's workspace. Run after 10-azure, by someone
# who is Databricks account admin and workspace admin (the Global Admin who
# created the workspace is both, after first sign-in to the account console).
# Settings come from config.yaml; names come from stack 10 (same naming, same suffix).

module "config" {
  source      = "../../modules/config"
  config_file = var.config_file
  env_file    = var.env_file
}

data "terraform_remote_state" "azure" {
  backend = "azurerm"
  config = merge(var.azure_state, {
    use_azuread_auth = true
  })
}

# Names from the current naming rules, for keys that stack 10's saved state does not
# have yet (added after stack 10 was last applied, e.g. secret_scope). Stack 10's saved
# names win, so suffixed names (storage, key vault) never change here.
module "naming" {
  source          = "../../modules/naming"
  client_code     = local.cfg.client.code
  environment     = local.cfg.client.environment
  location        = local.cfg.azure.location
  naming          = local.cfg.naming
  suffix_override = "x" # unused: every suffixed name comes from stack 10
}

locals {
  cfg   = module.config.config
  azure = data.terraform_remote_state.azure.outputs
  names = merge(module.naming.names, local.azure.names)

  catalog_name = local.cfg.unity_catalog.catalog_name != "" ? local.cfg.unity_catalog.catalog_name : local.names.catalog

  service_principals = merge(
    local.azure.gateway_identity == null ? {} : {
      gateway = {
        application_id  = local.azure.gateway_identity.client_id
        display_name    = local.names.sp_gateway
        workspace_admin = false
      }
    },
    local.azure.github_deploy_client_id == null ? {} : {
      deploy = {
        application_id  = local.azure.github_deploy_client_id
        display_name    = local.names.sp_deploy
        workspace_admin = true
        account_admin   = local.cfg.entra.github_deploy.infra_apply
      }
    },
  )

  mcp_oauth_clients = {
    for k, c in local.cfg.oauth.clients : k => {
      name          = lookup(local.names, "oauth_${k}", "${local.names.oauth_claude}-${k}")
      redirect_urls = c.redirect_urls
      scopes        = c.scopes
    }
  }
}

module "account" {
  source    = "../../modules/databricks-account"
  providers = { databricks = databricks.account }

  workspace_id               = local.azure.databricks_workspace_id
  groups                     = local.azure.groups
  workspace_admin_group_keys = local.cfg.databricks.workspace_admin_groups
  service_principals         = local.service_principals
  mcp_oauth_clients          = local.mcp_oauth_clients
  oauth_token_ttl = {
    access_minutes  = local.cfg.oauth.access_token_ttl_minutes
    refresh_minutes = local.cfg.oauth.refresh_token_ttl_minutes
  }
}

locals {
  automate         = local.cfg.automate
  group_names      = module.account.group_names
  admins_group     = local.group_names["admins"]
  user_group_names = [for k, n in local.group_names : n if k != "admins"]
  gateway_sp       = try([module.account.service_principal_application_ids["gateway"]], [])
  deploy_sp        = try([module.account.service_principal_application_ids["deploy"]], [])

  # Ask → Automate: who writes, and who needs read-only access to the sources.
  automate_writers = local.automate.enabled ? concat(
    [for k in local.automate.allowed_groups : local.group_names[k]],
    local.automate.run_as == "service_principal" ? local.gateway_sp : []
  ) : []
  automate_source_readers = local.automate.enabled ? {
    for s in local.automate.source_schemas : s => local.automate_writers
  } : {}

  # Role groups (entra.personas.<key>.schemas): schema => { group name => privileges }.
  role_schemas = distinct(flatten([for k, p in local.cfg.entra.personas : keys(try(p.schemas, {}))]))
  role_schema_grants = {
    for s in local.role_schemas : s => {
      for k, p in local.cfg.entra.personas : local.group_names[k] => try(p.schemas[s], []) if length(try(p.schemas[s], [])) > 0
    }
  }
}

# Every Unity Catalog object below is owned by the admins group, so whoever runs this
# stack must be in it. Entra group membership did not reach Databricks in time on the
# first real deploy (2026-11-18), so add the runner to the group directly.
# (verify) the workspace user id equals the account user id (identity federation).
data "databricks_current_user" "deployer" {
  count    = local.cfg.databricks.add_deployer_to_admins ? 1 : 0
  provider = databricks.workspace
}

resource "databricks_group_member" "deployer_admin" {
  count     = local.cfg.databricks.add_deployer_to_admins ? 1 : 0
  provider  = databricks.account
  group_id  = module.account.group_ids["admins"]
  member_id = data.databricks_current_user.deployer[0].id
}

module "unity_catalog" {
  source    = "../../modules/databricks-unity-catalog"
  providers = { databricks = databricks.workspace }

  names                     = local.names
  access_connector_id       = local.azure.access_connector_id
  container_urls            = local.azure.container_urls
  managed_storage_container = local.cfg.storage.managed_storage_container
  catalog_name              = local.catalog_name
  isolation_mode            = local.cfg.unity_catalog.isolation_mode
  schemas                   = local.cfg.unity_catalog.schemas
  semantic_schema           = local.cfg.unity_catalog.semantic_schema
  reader_privileges         = local.cfg.unity_catalog.reader_privileges
  tags                      = module.naming.tags
  admins_group_name         = local.admins_group
  deployer_principals       = local.deploy_sp
  reader_group_names        = local.user_group_names
  reader_service_principals = local.gateway_sp
  source_readers            = local.automate_source_readers
  schema_grants             = local.role_schema_grants

  # Groups must exist in the workspace before they can be granted anything, and the
  # runner must be in the admins group before objects are handed to it.
  depends_on = [module.account, databricks_group_member.deployer_admin]
}

module "workspace" {
  source    = "../../modules/databricks-workspace-config"
  providers = { databricks = databricks.workspace }

  warehouse_name                    = local.names.warehouse
  warehouse                         = local.cfg.warehouse
  admins_group_name                 = local.admins_group
  user_group_names                  = local.user_group_names
  service_principal_application_ids = concat(local.gateway_sp, local.deploy_sp)
  enable_genie_one_mcp              = local.cfg.genie_one_mcp.enabled
  genie_one_mcp_object              = local.cfg.genie_one_mcp.object_name
  tags                              = module.naming.tags

  # No module-level depends_on here: it defers the service principal data lookups
  # inside this module to apply time whenever anything upstream changes, and
  # Terraform then plans to replace the entitlements. The inputs above already
  # come from module.account outputs, which orders it correctly.
}

module "cost_control" {
  source = "../../modules/databricks-cost-control"
  count  = local.cfg.cost.enabled ? 1 : 0
  providers = {
    databricks.account   = databricks.account
    databricks.workspace = databricks.workspace
  }

  names              = local.names
  workspace_id       = local.azure.databricks_workspace_id
  alert_emails       = local.cfg.client.alert_emails
  policy_user_groups = [local.admins_group]
  settings           = local.cfg.databricks_cost
  tags               = module.naming.tags

  depends_on = [module.account]
}

# Optional add-on: Ask → Automate (automate.enabled). docs/AUTOMATE.md
module "automate" {
  source = "../../modules/databricks-automate"
  count  = local.automate.enabled ? 1 : 0
  providers = {
    databricks.account   = databricks.account
    databricks.workspace = databricks.workspace
  }

  catalog_name          = local.automate.catalog_name != "" ? local.automate.catalog_name : local.names.automate_catalog
  cluster_policy_name   = local.names.automate_cluster_policy
  budget_name           = local.names.automate_budget
  managed_storage_url   = local.azure.container_urls[local.cfg.storage.managed_storage_container]
  isolation_mode        = local.cfg.unity_catalog.isolation_mode
  team_schemas          = local.automate.team_schemas
  personal_schemas      = local.automate.personal_schemas
  run_as                = local.automate.run_as
  admins_group_name     = local.admins_group
  allowed_group_names   = [for k in local.automate.allowed_groups : local.group_names[k]]
  reader_group_names    = [for k in local.automate.reader_groups : local.group_names[k]]
  gateway_principals    = local.gateway_sp
  deployer_principals   = local.deploy_sp
  node_types            = local.cfg.databricks_cost.node_types
  workspace_id          = local.azure.databricks_workspace_id
  budget_usd            = local.automate.budget_usd
  alert_emails          = local.cfg.client.alert_emails
  enable_system_tables  = local.automate.audit.system_tables
  enable_system_schemas = local.automate.audit.enable_system_schemas
  tags                  = module.naming.tags

  depends_on = [module.unity_catalog]
}

# Optional: ingestion with dlt (ingestion.enabled). docs/INGESTION.md
module "ingestion" {
  source    = "../../modules/databricks-ingestion"
  count     = local.cfg.ingestion.enabled ? 1 : 0
  providers = { databricks = databricks.workspace }

  scope_name        = local.cfg.ingestion.secret_scope != "" ? local.cfg.ingestion.secret_scope : local.names.secret_scope
  key_vault_backed  = local.cfg.ingestion.key_vault_backed
  key_vault_id      = local.azure.key_vault_id
  key_vault_uri     = try(local.azure.key_vault_uri, "https://${local.azure.key_vault_name}.vault.azure.net/") # stack 10 states from before key_vault_uri existed
  reader_principals = concat([for k in local.cfg.ingestion.reader_groups : local.group_names[k]], local.deploy_sp)
  catalog_name      = module.unity_catalog.catalog_name
  landing = {
    volume_name = local.cfg.ingestion.landing_volume
    schema_name = local.cfg.ingestion.landing_schema
    storage_url = "${local.azure.container_urls["landing"]}${local.cfg.ingestion.landing_folder}"
    owner       = local.admins_group
  }

  # The volume sits in the landing external location and the landing schema.
  depends_on = [module.account, module.unity_catalog]
}
