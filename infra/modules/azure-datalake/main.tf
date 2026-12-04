# ADLS Gen2 for raw files and Unity Catalog managed storage, plus the Databricks
# Access Connector that lets Unity Catalog use the storage through a managed
# identity instead of keys.

resource "azurerm_storage_account" "lake" {
  name                            = var.names.storage_account
  resource_group_name             = var.resource_group_name
  location                        = var.location
  account_tier                    = var.storage.account_tier
  account_replication_type        = var.storage.replication
  account_kind                    = "StorageV2" # required for ADLS Gen2
  access_tier                     = var.storage.access_tier
  is_hns_enabled                  = true # ADLS Gen2 (hierarchical namespace), required by Unity Catalog
  min_tls_version                 = var.storage.min_tls_version
  allow_nested_items_to_be_public = false
  shared_access_key_enabled       = var.storage.shared_access_key_enabled
  public_network_access_enabled   = var.storage.public_network_access

  blob_properties {
    delete_retention_policy {
      days = var.storage.blob_soft_delete_days
    }
    container_delete_retention_policy {
      days = var.storage.container_soft_delete_days
    }
  }

  tags = var.tags
}

resource "azurerm_storage_data_lake_gen2_filesystem" "containers" {
  for_each           = toset(var.storage.containers)
  name               = each.value
  storage_account_id = azurerm_storage_account.lake.id
}

resource "azurerm_databricks_access_connector" "this" {
  count               = var.create_databricks_access_connector ? 1 : 0
  name                = var.names.databricks_access_connector
  resource_group_name = var.resource_group_name
  location            = var.location
  tags                = var.tags

  identity {
    type = "SystemAssigned"
  }
}

# Unity Catalog reads and writes through the access connector's identity.
resource "azurerm_role_assignment" "connector_blob" {
  count                = var.create_databricks_access_connector ? 1 : 0
  scope                = azurerm_storage_account.lake.id
  role_definition_name = "Storage Blob Data Contributor"
  principal_id         = azurerm_databricks_access_connector.this[0].identity[0].principal_id
}

# File events on external locations (recommended by Databricks). (verify still recommended)
resource "azurerm_role_assignment" "connector_queue" {
  count                = var.create_databricks_access_connector ? 1 : 0
  scope                = azurerm_storage_account.lake.id
  role_definition_name = "Storage Queue Data Contributor"
  principal_id         = azurerm_databricks_access_connector.this[0].identity[0].principal_id
}

resource "azurerm_role_assignment" "connector_eventgrid" {
  count                = var.create_databricks_access_connector ? 1 : 0
  scope                = var.resource_group_id
  role_definition_name = "EventGrid EventSubscription Contributor"
  principal_id         = azurerm_databricks_access_connector.this[0].identity[0].principal_id
}
