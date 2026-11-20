output "storage_account_id" {
  value = azurerm_storage_account.lake.id
}

output "storage_account_name" {
  value = azurerm_storage_account.lake.name
}

output "container_urls" {
  description = "abfss:// URLs per container, for Unity Catalog external locations."
  value = {
    for c in var.storage.containers :
    c => "abfss://${c}@${azurerm_storage_account.lake.name}.dfs.core.windows.net/"
  }
}

output "access_connector_id" {
  value = try(azurerm_databricks_access_connector.this[0].id, null)
}
