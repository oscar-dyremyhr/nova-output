# Read by stacks 20-databricks and 30-gateway through terraform_remote_state,
# and printed for the onboarding runbook.

output "platform" {
  value = local.cfg.platform.type
}

output "tenant_id" {
  value = local.cfg.azure.tenant_id
}

output "subscription_id" {
  value = local.cfg.azure.subscription_id
}

output "client_code" {
  value = local.cfg.client.code
}

output "environment" {
  value = local.cfg.client.environment
}

output "names" {
  description = "Every resolved resource name (also used by stacks 20 and 30)."
  value       = local.names
}

output "tags" {
  value = local.tags
}

output "resource_group_name" {
  value = module.foundation.resource_group_name
}

output "location" {
  value = module.foundation.location
}

output "key_vault_id" {
  value = module.foundation.key_vault_id
}

output "key_vault_uri" {
  description = "Used by stack 20 for the Key Vault-backed secret scope (ingestion)."
  value       = module.foundation.key_vault_uri
}

output "key_vault_name" {
  value = module.foundation.key_vault_name
}

output "log_analytics_workspace_id" {
  value = module.foundation.log_analytics_workspace_id
}

output "application_insights_connection_string" {
  value     = module.foundation.application_insights_connection_string
  sensitive = true
}

output "storage_account_name" {
  value = module.datalake.storage_account_name
}

output "container_urls" {
  value = module.datalake.container_urls
}

output "access_connector_id" {
  value = module.datalake.access_connector_id
}

output "databricks_workspace_resource_id" {
  value = try(module.databricks[0].workspace_id, null)
}

output "databricks_workspace_id" {
  value = try(module.databricks[0].workspace_numeric_id, null)
}

output "databricks_workspace_url" {
  value = try(module.databricks[0].workspace_url, null)
}

output "groups" {
  value = module.entra.groups
}

output "gateway_api_client_id" {
  value = module.entra.gateway_api_client_id
}

output "gateway_api_scope" {
  value = module.entra.gateway_api_scope
}

output "copilot_client_id" {
  value = module.entra.copilot_client_id
}

output "github_deploy_client_id" {
  value = module.entra.github_deploy_client_id
}

output "gateway_identity" {
  value = local.cfg.gateway_identity.enabled ? {
    id           = azurerm_user_assigned_identity.gateway[0].id
    client_id    = azurerm_user_assigned_identity.gateway[0].client_id
    principal_id = azurerm_user_assigned_identity.gateway[0].principal_id
  } : null
}
