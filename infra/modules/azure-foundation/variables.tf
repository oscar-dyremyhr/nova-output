variable "names" {
  description = "Resolved names (naming module output)."
  type        = map(string)
}

variable "location" {
  type = string
}

variable "tags" {
  type = map(string)
}

variable "log_analytics" {
  description = "config.yaml: log_analytics"
  type = object({
    sku            = string
    retention_days = number
    daily_quota_gb = number
  })
}

variable "application_insights" {
  description = "config.yaml: application_insights"
  type = object({
    application_type    = string
    retention_days      = number
    sampling_percentage = number
  })
}

variable "key_vault" {
  description = "config.yaml: key_vault"
  type = object({
    sku                        = string
    purge_protection           = bool
    soft_delete_retention_days = number
    public_network_access      = bool
  })
}
