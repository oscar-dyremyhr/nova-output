# Azure Databricks workspace. New workspaces are attached to the region's Unity
# Catalog metastore automatically when the account has automatic enablement on
# (the default for new accounts). (verify on first deploy)
# No VNet injection in the scaffold: see docs/WHAT_GETS_DEPLOYED.md > Production hardening.

resource "azurerm_databricks_workspace" "this" {
  name                          = var.names.databricks_workspace
  resource_group_name           = var.resource_group_name
  location                      = var.location
  sku                           = var.workspace.sku
  managed_resource_group_name   = var.names.databricks_managed_rg
  public_network_access_enabled = var.workspace.public_network_access

  custom_parameters {
    no_public_ip = var.workspace.no_public_ip
  }

  tags = var.tags
}

resource "azurerm_monitor_diagnostic_setting" "workspace" {
  count                      = var.workspace.diagnostic_logs_enabled ? 1 : 0
  name                       = "to-log-analytics"
  target_resource_id         = azurerm_databricks_workspace.this.id
  log_analytics_workspace_id = var.log_analytics_workspace_id

  dynamic "enabled_log" {
    for_each = toset(var.workspace.diagnostic_log_categories)
    content {
      category = enabled_log.value
    }
  }
}
