output "workspace_url" {
  value = local.azure.databricks_workspace_url

  precondition {
    condition     = local.cfg.platform.type == "databricks"
    error_message = "platform.type in config.yaml is not databricks; use the stack for ${local.cfg.platform.type} (docs/PLATFORMS.md)."
  }

  precondition {
    condition     = can(regex("^[0-9a-fA-F-]{36}$", local.cfg.databricks.account_id))
    error_message = "databricks.account_id in config.yaml must be the Databricks account id (GUID) from accounts.azuredatabricks.net."
  }
}

output "workspace_id" {
  value = local.azure.databricks_workspace_id
}

output "catalog_name" {
  value = module.unity_catalog.catalog_name
}

output "warehouse_id" {
  value = module.workspace.warehouse_id
}

output "warehouse_http_path" {
  value = module.workspace.warehouse_http_path
}

output "group_names" {
  value = module.account.group_names
}

output "mcp_oauth_client_ids" {
  description = "Paste into Claude (Add custom connector > Advanced > OAuth client id)."
  value       = module.account.mcp_oauth_client_ids
}

output "genie_one_mcp_url" {
  description = "Genie One MCP endpoint (verify; the object did not exist on a new workspace 2026-11-18). Use the Genie space MCP URL printed by make genie-space instead."
  value       = "${local.azure.databricks_workspace_url}/ai-gateway/mcp-services/${local.cfg.genie_one_mcp.object_name}?o=${local.azure.databricks_workspace_id}"
}

output "automate_catalog" {
  description = "Ask → Automate catalog (null when the add-on is off)."
  value       = try(module.automate[0].catalog_name, null)
}

output "ingest_landing_path" {
  description = "Landing zone volume for `landing: adls` tables (null when ingestion is off)."
  value       = try(module.ingestion[0].landing_path, null)
}

output "ingest_secret_scope" {
  description = "Secret scope the nova-ingest job reads (null when ingestion is off)."
  value       = try(module.ingestion[0].scope_name, null)
}
