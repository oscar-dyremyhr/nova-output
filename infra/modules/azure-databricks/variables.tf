variable "names" {
  type = map(string)
}

variable "resource_group_name" {
  type = string
}

variable "location" {
  type = string
}

variable "tags" {
  type = map(string)
}

variable "log_analytics_workspace_id" {
  type = string
}

variable "workspace" {
  description = "config.yaml: databricks_workspace"
  type = object({
    sku                       = string
    public_network_access     = bool
    no_public_ip              = bool
    diagnostic_logs_enabled   = bool
    diagnostic_log_categories = list(string)
  })
}
