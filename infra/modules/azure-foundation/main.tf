# Resource group, monitoring and Key Vault. Every name and setting comes from the
# client's config.yaml (via the config and naming modules).

data "azurerm_client_config" "current" {}

resource "azurerm_resource_group" "this" {
  name     = var.names.resource_group
  location = var.location
  tags     = var.tags
}

resource "azurerm_log_analytics_workspace" "this" {
  name                = var.names.log_analytics
  location            = azurerm_resource_group.this.location
  resource_group_name = azurerm_resource_group.this.name
  sku                 = var.log_analytics.sku
  retention_in_days   = var.log_analytics.retention_days
  daily_quota_gb      = var.log_analytics.daily_quota_gb
  tags                = var.tags
}

resource "azurerm_application_insights" "this" {
  name                = var.names.application_insights
  location            = azurerm_resource_group.this.location
  resource_group_name = azurerm_resource_group.this.name
  workspace_id        = azurerm_log_analytics_workspace.this.id
  application_type    = var.application_insights.application_type
  retention_in_days   = var.application_insights.retention_days
  sampling_percentage = var.application_insights.sampling_percentage
  tags                = var.tags
}

resource "azurerm_key_vault" "this" {
  name                          = var.names.key_vault
  location                      = azurerm_resource_group.this.location
  resource_group_name           = azurerm_resource_group.this.name
  tenant_id                     = data.azurerm_client_config.current.tenant_id
  sku_name                      = var.key_vault.sku
  rbac_authorization_enabled    = true
  purge_protection_enabled      = var.key_vault.purge_protection
  soft_delete_retention_days    = var.key_vault.soft_delete_retention_days
  public_network_access_enabled = var.key_vault.public_network_access
  tags                          = var.tags
}

# Whoever runs Terraform can manage secrets (needed to write secrets from stack 10).
resource "azurerm_role_assignment" "kv_admin_deployer" {
  scope                = azurerm_key_vault.this.id
  role_definition_name = "Key Vault Secrets Officer"
  principal_id         = data.azurerm_client_config.current.object_id
}
