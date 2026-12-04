# Stack 30-gateway: the Nova MCP gateway (Path B) on Azure Container Apps.
# Optional. Only needed for the public demo, Copilot Studio / Teams, mixed
# estates or when the client wants Nova's answer card and audit trail.

module "config" {
  source      = "../../modules/config"
  config_file = var.config_file
  env_file    = var.env_file
}

data "terraform_remote_state" "azure" {
  backend = "azurerm"
  config  = merge(var.azure_state, { use_azuread_auth = true })
}

data "terraform_remote_state" "databricks" {
  backend = "azurerm"
  config = merge(var.azure_state, {
    key              = var.databricks_state_key
    use_azuread_auth = true
  })
}

locals {
  cfg        = module.config.config
  azure      = data.terraform_remote_state.azure.outputs
  databricks = data.terraform_remote_state.databricks.outputs
}

module "gateway" {
  source = "../../modules/azure-gateway"

  names                                  = local.azure.names
  resource_group_name                    = local.azure.resource_group_name
  location                               = local.azure.location
  tags                                   = local.azure.tags
  log_analytics_workspace_id             = local.azure.log_analytics_workspace_id
  application_insights_connection_string = local.azure.application_insights_connection_string
  identity_id                            = local.azure.gateway_identity.id
  identity_client_id                     = local.azure.gateway_identity.client_id
  identity_principal_id                  = local.azure.gateway_identity.principal_id
  gateway                                = { for k, v in local.cfg.gateway : k => v if !contains(["mode", "environment"], k) }

  # Contract with the gateway app (see docs/GATEWAY_CONTRACT.md).
  environment = merge({
    NOVA_MODE               = local.cfg.gateway.mode
    NOVA_CLIENT             = local.azure.client_code
    DATABRICKS_HOST         = local.databricks.workspace_url
    DATABRICKS_WAREHOUSE_ID = local.databricks.warehouse_id
    DATABRICKS_CATALOG      = local.databricks.catalog_name
    DATABRICKS_SCHEMA       = local.cfg.unity_catalog.semantic_schema
    DATABRICKS_AUTH         = "azure-managed-identity"
    ENTRA_TENANT_ID         = local.azure.tenant_id
    ENTRA_AUDIENCE          = local.azure.gateway_api_client_id
    ENTRA_SCOPE             = local.azure.gateway_api_scope
    KEY_VAULT_NAME          = local.azure.key_vault_name
    NOVA_GROUP_MAP          = jsonencode({ for k, g in local.azure.groups : g.object_id => k })
  }, local.cfg.gateway.environment)
}
