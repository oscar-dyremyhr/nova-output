output "group_names" {
  description = "Group key => Databricks display name (what Unity Catalog grants use)."
  value       = { for k, g in databricks_group.this : k => g.display_name }
}

output "service_principal_application_ids" {
  description = "SP key => application id (what Unity Catalog grants use for service principals)."
  value       = { for k, sp in databricks_service_principal.this : k => sp.application_id }
}

output "service_principal_ids" {
  value = { for k, sp in databricks_service_principal.this : k => sp.id }
}

output "mcp_oauth_client_ids" {
  description = "Client ids to paste into Claude / ChatGPT when adding the Genie connector."
  value       = { for k, a in databricks_custom_app_integration.mcp_clients : k => a.client_id }
}

output "group_ids" {
  description = "Group key => Databricks account group id."
  value       = { for k, g in databricks_group.this : k => g.id }
}
