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

variable "application_insights_connection_string" {
  type      = string
  sensitive = true
}

variable "identity_id" {
  description = "Resource id of the gateway's user-assigned managed identity (created in 10-azure)."
  type        = string
}

variable "identity_client_id" {
  type = string
}

variable "identity_principal_id" {
  type = string
}

variable "gateway" {
  description = "config.yaml: gateway"
  type = object({
    image            = string
    port             = number
    cpu              = number
    memory           = string
    min_replicas     = number
    max_replicas     = number
    revision_mode    = string
    external_ingress = bool
    transport        = string
    registry_sku     = string
  })
}

variable "environment" {
  description = "Plain (non-secret) environment variables for the gateway."
  type        = map(string)
}
