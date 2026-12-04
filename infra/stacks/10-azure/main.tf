# Stack 10-azure: everything in Azure and Entra ID that does not need a running
# Databricks workspace. Run by a person who is Owner on the subscription and
# Global Administrator (or Application + Groups Administrator) in the tenant.
# Every name and setting comes from clients/<client>/config.yaml.

module "config" {
  source      = "../../modules/config"
  config_file = var.config_file
  env_file    = var.env_file
}

module "naming" {
  source      = "../../modules/naming"
  client_code = local.cfg.client.code
  environment = local.cfg.client.environment
  location    = local.cfg.azure.location
  naming      = local.cfg.naming
}

locals {
  cfg           = module.config.config
  names         = module.naming.names
  is_databricks = local.cfg.platform.type == "databricks"

  tags = merge(module.naming.tags, {
    client      = local.cfg.client.code
    environment = local.cfg.client.environment
    owner       = local.cfg.client.owner_email
    managed_by  = "terraform"
  }, local.cfg.client.extra_tags)

  # Two fixed groups plus one per persona. Keys are stable; names follow the naming template.
  groups = merge({
    admins = {
      display_name = module.naming.group_name_for_role["admins"]
      description  = "Nova administrators: manage the Databricks workspace, metric views and connectors."
    }
    users = {
      display_name = module.naming.group_name_for_role["users"]
      description  = "Everyone allowed to ask Nova questions (Genie and the Nova gateway)."
    }
    }, {
    for k, p in local.cfg.entra.personas : k => {
      display_name = join(module.naming.separator, compact([module.naming.group_prefix, p.name]))
      description  = p.description
    }
  })
}

module "foundation" {
  source = "../../modules/azure-foundation"

  names                = local.names
  location             = local.cfg.azure.location
  tags                 = local.tags
  log_analytics        = local.cfg.log_analytics
  application_insights = local.cfg.application_insights
  key_vault            = local.cfg.key_vault
}

# Optional (cost.enabled). `make budget` applies this first, so alerts exist
# before anything that costs money.
module "cost_control" {
  source = "../../modules/azure-cost-control"
  count  = local.cfg.cost.enabled ? 1 : 0

  names                   = local.names
  action_group_short_name = module.naming.action_group_short_name
  resource_group_name     = module.foundation.resource_group_name
  resource_group_id       = module.foundation.resource_group_id
  subscription_id         = local.cfg.azure.subscription_id
  tags                    = local.tags
  alert_emails            = local.cfg.client.alert_emails
  cost                    = local.cfg.cost
}

module "datalake" {
  source = "../../modules/azure-datalake"

  names               = local.names
  resource_group_name = module.foundation.resource_group_name
  resource_group_id   = module.foundation.resource_group_id
  location            = module.foundation.location
  tags                = local.tags
  storage             = local.cfg.storage

  create_databricks_access_connector = local.is_databricks
}

# Only when platform.type = databricks. Fabric/Snowflake stacks bring their own (docs/PLATFORMS.md).
module "databricks" {
  source = "../../modules/azure-databricks"
  count  = local.is_databricks ? 1 : 0

  names                      = local.names
  resource_group_name        = module.foundation.resource_group_name
  location                   = module.foundation.location
  tags                       = local.tags
  log_analytics_workspace_id = module.foundation.log_analytics_workspace_id
  workspace                  = local.cfg.databricks_workspace
}

module "entra" {
  source = "../../modules/entra-identity"

  names               = local.names
  groups              = local.groups
  group_members       = local.cfg.entra.group_members
  grant_admin_consent = local.cfg.entra.grant_admin_consent
  gateway_api         = local.cfg.entra.gateway_api
  copilot_client      = local.cfg.entra.copilot_client
  databricks_obo = {
    enabled                       = local.cfg.automate.enabled && local.cfg.automate.run_as == "user" && local.cfg.gateway_identity.enabled
    gateway_identity_principal_id = try(azurerm_user_assigned_identity.gateway[0].principal_id, "")
  }
  github_deploy = merge(local.cfg.entra.github_deploy, {
    # GitHub environment = client folder name, e.g. frontstage
    environment = "${local.cfg.client.code}-${local.cfg.client.environment}"
  })
}

# ── Gateway identity (Path B) ──────────────────────────────────────────────────
# Created here, not in 30-gateway, because stack 20 registers it in Databricks.

resource "azurerm_user_assigned_identity" "gateway" {
  count               = local.cfg.gateway_identity.enabled ? 1 : 0
  name                = local.names.gateway_identity
  resource_group_name = module.foundation.resource_group_name
  location            = module.foundation.location
  tags                = local.tags
}

resource "azurerm_role_assignment" "gateway_kv_secrets" {
  count                = local.cfg.gateway_identity.enabled ? 1 : 0
  scope                = module.foundation.key_vault_id
  role_definition_name = "Key Vault Secrets User"
  principal_id         = azurerm_user_assigned_identity.gateway[0].principal_id
}

# ── GitHub Actions deploy identity: Azure roles ────────────────────────────────
# Default: Contributor on Nova's resource group only. It runs bundle deploys; infra changes
# (stacks 10/20/30) stay with a human admin. infra_apply: true widens it (below).

resource "azurerm_role_assignment" "github_contributor" {
  count                = local.cfg.entra.github_deploy.repository == "" ? 0 : 1
  scope                = local.github_infra ? "/subscriptions/${local.cfg.azure.subscription_id}" : module.foundation.resource_group_id
  role_definition_name = "Contributor"
  principal_id         = module.entra.github_deploy_object_id
}

# github_deploy.infra_apply: the pipeline applies stacks 10/20/30 itself. It then also needs to
# assign roles (Role Based Access Control Administrator, the narrower sibling of User Access
# Administrator) and to read/write Terraform state for this environment.
locals {
  github_infra   = local.cfg.entra.github_deploy.repository != "" && local.cfg.entra.github_deploy.infra_apply
  state_rg_scope = "/subscriptions/${local.cfg.azure.subscription_id}/resourceGroups/${local.cfg.state.resource_group_name != "" ? local.cfg.state.resource_group_name : local.names.tfstate_resource_group}"
}

resource "azurerm_role_assignment" "github_rbac_admin" {
  count                = local.github_infra ? 1 : 0
  scope                = "/subscriptions/${local.cfg.azure.subscription_id}"
  role_definition_name = "Role Based Access Control Administrator"
  principal_id         = module.entra.github_deploy_object_id
}

# State: the pipeline reads stack outputs for bundle deploys (Reader), and writes state only
# when it applies the stacks itself. (verify: Reader is enough for terraform output with Entra auth)
resource "azurerm_role_assignment" "github_state" {
  count                = local.cfg.entra.github_deploy.repository == "" ? 0 : 1
  scope                = local.state_rg_scope
  role_definition_name = local.github_infra ? "Storage Blob Data Contributor" : "Storage Blob Data Reader"
  principal_id         = module.entra.github_deploy_object_id
}

# ── Secrets into Key Vault ─────────────────────────────────────────────────────

# RBAC on a new Key Vault takes a little while to apply.
resource "time_sleep" "kv_rbac" {
  depends_on      = [module.foundation]
  create_duration = "60s"
}

resource "azurerm_key_vault_secret" "copilot_client_secret" {
  count        = local.cfg.entra.copilot_client.enabled ? 1 : 0
  name         = "copilot-client-secret"
  value        = module.entra.copilot_client_secret
  key_vault_id = module.foundation.key_vault_id
  content_type = "Entra client secret for Copilot Studio OAuth (app: ${local.names.entra_app_copilot})"
  depends_on   = [time_sleep.kv_rbac]
}

# ── Ingestion with dlt (optional, ingestion.enabled) ───────────────────────────
# Source passwords and API keys live in this Key Vault. Stack 20 creates a
# Key Vault-backed Databricks secret scope over it; Databricks reads the vault as
# its first-party "AzureDatabricks" application, so that app needs read access.
# The admins group may write secrets (the client types them; Nova never sees them).

locals {
  ingest_key_vault = local.is_databricks && local.cfg.ingestion.enabled && local.cfg.ingestion.key_vault_backed
}

# Microsoft's fixed application id for Azure Databricks, the same in every tenant.
# (verify) Key Vault Secrets User is enough for a Key Vault-backed scope on an RBAC vault.
data "azuread_service_principal" "azure_databricks" {
  count     = local.ingest_key_vault ? 1 : 0
  client_id = "2ff814a6-3304-4ab8-85cb-cd0e6f879c1d"
}

resource "azurerm_role_assignment" "azure_databricks_kv_secrets" {
  count                = local.ingest_key_vault ? 1 : 0
  scope                = module.foundation.key_vault_id
  role_definition_name = "Key Vault Secrets User"
  principal_id         = data.azuread_service_principal.azure_databricks[0].object_id
}

resource "azurerm_role_assignment" "admins_kv_secrets_officer" {
  count                = local.ingest_key_vault ? 1 : 0
  scope                = module.foundation.key_vault_id
  role_definition_name = "Key Vault Secrets Officer"
  principal_id         = module.entra.groups["admins"].object_id
}
