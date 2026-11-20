variable "names" {
  type = map(string)
}

variable "resource_group_name" {
  type = string
}

variable "resource_group_id" {
  type = string
}

variable "location" {
  type = string
}

variable "tags" {
  type = map(string)
}

variable "storage" {
  description = "config.yaml: storage"
  type = object({
    account_tier               = string
    replication                = string
    access_tier                = string
    min_tls_version            = string
    shared_access_key_enabled  = bool
    public_network_access      = bool
    blob_soft_delete_days      = number
    container_soft_delete_days = number
    containers                 = list(string)
    managed_storage_container  = string
  })
}

variable "create_databricks_access_connector" {
  description = "Create the Databricks access connector (only when platform.type = databricks)."
  type        = bool
}
